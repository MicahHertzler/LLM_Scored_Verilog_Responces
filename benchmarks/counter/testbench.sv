`timescale 1ns/1ps
`default_nettype none

module testbench;
    logic clk;
    logic reset;
    logic enable;
    logic [7:0] count;

    integer passedTests;
    integer failedTests;
    integer resultFile;

    counter dut (
        .clk(clk),
        .reset(reset),
        .enable(enable),
        .count(count)
    );

    always #5 clk = ~clk;

    task automatic checkCount(
        input logic [7:0] expectedValue,
        input string testName
    );
        begin
            if (count === expectedValue) begin
                passedTests = passedTests + 1;
                $display("PASS: %s expected=%0d actual=%0d", testName, expectedValue, count);
            end else begin
                failedTests = failedTests + 1;
                $display("FAIL: %s expected=%0d actual=%0d", testName, expectedValue, count);
            end
        end
    endtask

    initial begin
        clk = 1'b0;
        reset = 1'b0;
        enable = 1'b0;
        passedTests = 0;
        failedTests = 0;

        reset = 1'b1;
        enable = 1'b1;
        @(posedge clk);
        #1;
        checkCount(8'd0, "synchronous reset has priority");

        reset = 1'b0;
        enable = 1'b0;
        @(posedge clk);
        #1;
        checkCount(8'd0, "hold when disabled");

        enable = 1'b1;
        @(posedge clk);
        #1;
        checkCount(8'd1, "first increment");

        @(posedge clk);
        #1;
        checkCount(8'd2, "second increment");

        enable = 1'b0;
        @(posedge clk);
        #1;
        checkCount(8'd2, "hold after incrementing");

        reset = 1'b1;
        @(posedge clk);
        #1;
        checkCount(8'd0, "reset after activity");

        resultFile = $fopen("reports/simulationResults.json", "w");

        if (resultFile == 0) begin
            $display("ERROR: Could not open simulationResults.json");
            $finish(2);
        end

        $fwrite(
            resultFile,
            "{\"passedTests\": %0d, \"failedTests\": %0d}\n",
            passedTests,
            failedTests
        );
        $fclose(resultFile);

        if (failedTests == 0)
            $display("BENCHMARK_STATUS: PASS");
        else
            $display("BENCHMARK_STATUS: FAIL");

        $finish;
    end
endmodule

`default_nettype wire
